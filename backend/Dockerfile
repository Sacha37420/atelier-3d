# atelier-3d — backend Django/Celery : CAO (build123d, cadquery, FreeCAD), FastSAM,
# pymeshlab, trimesh, ffmpeg.
#
# La reconstruction photo → maillage (COLMAP + OpenMVS) ne tourne plus ici depuis le
# chantier atelier-3d-modal (lots 2 et 3, 2026-12-14) : elle calcule sur le GPU du compte
# Modal de chaque utilisateur (service `recon3d` d'oauth-hub ; client api/lab_ai_jobs.py).
# COLMAP, OpenMVS, Eigen/CGAL/VCG compilés et leurs dépendances apt ont donc quitté l'image ;
# il n'y a plus aucune compilation de C++ dans ce build.
#
# Bibliothèques système gardées : vérifiées le 2026-12-14 sur l'image précédente (ldd de
# toutes les bibliothèques de dist-packages, de /opt/freecad et de ffmpeg, rapportées à leurs
# paquets par dpkg -S) contre ce que les apt-get ci-dessous installent sur ubuntu:24.04
# (apt-get install -s). Deux paquets n'étaient là que par les dépendances de COLMAP/OpenMVS
# et sont donc nommés : libopengl0 (libOpenGL.so.0, lu par les greffons de pymeshlab, dont
# libio_base) et libtbb12 (couche de fils TBB de numba). Toutes les roues pip sont des
# manylinux ou du pur Python (aucune compilation) ; cq_gears s'installe depuis git.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive

# --- git + certificats (pip install de cq_gears depuis GitHub, téléchargements https) ---
RUN apt-get update && apt-get install -y --no-install-recommends \
    git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# --- ffmpeg (extraction de frames vidéo, Lot 1) + Python 3.12 + libs GL/X headless
#     (requises par pymeshlab même sans affichage) + python-is-python3 pour
#     que `python manage.py` fonctionne comme sur le reste du lab ---
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg python3.12 python3-pip python-is-python3 \
    libgl1 libopengl0 libglib2.0-0 libsm6 libxext6 libxrender1 libgomp1 libtbb12 \
    && rm -rf /var/lib/apt/lists/*

# --- Segmentation 2D zero-shot (Lot 4, module Bâtiments) : FastSAM (ultralytics),
#     torch/torchvision CPU-only. Wheel dédiée download.pytorch.org, PAS le
#     wheel PyPI par défaut (embarque CUDA — inutile et bien plus volumineux
#     sur ce matériel). Validé avant d'écrire ce module (cf. facade.py) : torch
#     tourne sans crash sur le CPU cible (contrairement à open3d, Lot 2). curl +
#     libxcb1 : requis par opencv-python (dépendance d'ultralytics), absent des
#     libs GL headless déjà installées ci-dessus.
RUN apt-get update && apt-get install -y --no-install-recommends curl libxcb1 \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir --break-system-packages \
    torch==2.13.0 torchvision==0.28.0 --index-url https://download.pytorch.org/whl/cpu

# Poids FastSAM-s (~23 Mo) téléchargés une fois au build, PAS au runtime d'un
# job (cf. facade.py : un job de plusieurs heures ne doit pas pouvoir échouer
# sur un flake réseau pour une ressource déjà disponible dans l'image, même
# logique que les outils natifs installés au build).
RUN mkdir -p /opt/fastsam && curl -sSL --fail -o /opt/fastsam/FastSAM-s.pt \
    https://github.com/ultralytics/assets/releases/download/v8.4.0/FastSAM-s.pt

# ──────────────────────────────────────────────────────────────────────────────
# Lot 5 — Conception CAO manuelle : build123d (noyau OCCT) + cq_gears (denture)
# + FreeCAD >= 1.0 headless (Assembly/OndselSolver). Validé au spike Lot 5.0
# (dev/atelier-3d-spike/lot5/, voir aussi la mémoire atelier-3d-lot5-spike-findings).
# ──────────────────────────────────────────────────────────────────────────────

# cadquery embarque cadquery-ocp (bindings OCCT avec VTK). build123d dépend par
# défaut de cadquery-ocp-novtk (même OCCT, sans VTK) — installer les deux
# provoquerait une collision de fichiers dans le même site-packages (module OCP).
# On installe cadquery en premier (pour cq_gears), puis build123d en --no-deps
# pour réutiliser l'OCP déjà en place — vérifié au spike : l'import fonctionne
# malgré la variante VTK, aucun repli par export/import STEP nécessaire (cq_gears
# génère directement une forme OCCT intégrable telle quelle dans build123d).
# Versions épinglées : cadquery 2.8 impose cadquery-ocp 7.9.x, mais build123d
# >= 0.12, ocp_gordon >= 0.3 et ocpsvg >= 0.7 visent OCP 8.0 (import de
# OCP.collections, absent de 7.9). Le --no-deps de build123d masque ce conflit
# au build : le backend plantait au démarrage (constaté le 2026-09-28 au premier
# rebuild sans cache après la sortie de build123d 0.13). N'en relever une que
# quand cadquery passe lui-même à OCP 8.
RUN pip install --no-cache-dir --break-system-packages cadquery && \
    pip install --no-cache-dir --break-system-packages \
    "git+https://github.com/meadiode/cq_gears.git" && \
    pip install --no-cache-dir --break-system-packages --no-deps "build123d==0.11.1" && \
    pip install --no-cache-dir --break-system-packages \
    typing_extensions "ezdxf>=1.1.0" anytree svgpathtools ipython \
    "ocpsvg==0.6.0" "ocp_gordon==0.2.2" trianglesolver sympy scikit-learn webcolors requests lib3mf

# --- FreeCAD >= 1.0 headless (workbench Assembly/OndselSolver, Job CAD_ASSEMBLE) :
# le paquet apt d'Ubuntu 24.04 est antérieur à 1.0 (pas de workbench Assembly) —
# AppImage officielle requise. Extraite au build (--appimage-extract, ne
# nécessite PAS de FUSE/--device : vérifié au spike, fonctionne en sandbox Docker
# sans /dev/fuse) plutôt que stockée + extraite au runtime : le worker Celery est
# un process long-lived, l'extraction une fois pour toutes au build évite ~20-30s
# de coût à chaque (re)démarrage du container. Invoquée en sous-processus
# (`freecadcmd`, cf. cad_assemble.py) et jamais importée dans le process Django :
# l'AppImage embarque son propre Python 3.11, différent du 3.12 du reste du
# backend — binaire externe appelé en sous-processus, jamais importé.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libx11-6 libxkbcommon0 libxkbcommon-x11-0 libfontconfig1 fontconfig \
    libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 \
    libxcb-render-util0 libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 libdbus-1-3 \
    && rm -rf /var/lib/apt/lists/*
RUN curl -sSL --fail -o /tmp/FreeCAD.AppImage \
    https://github.com/FreeCAD/FreeCAD/releases/download/1.1.3/FreeCAD_1.1.3-Linux-x86_64-py311.AppImage && \
    echo "3a853eb69ee595f779f2255dbf80a765926981d8ff68903cefee4dfb03a8f5ef  /tmp/FreeCAD.AppImage" | sha256sum -c - && \
    chmod +x /tmp/FreeCAD.AppImage && \
    cd /opt && /tmp/FreeCAD.AppImage --appimage-extract && \
    mv /opt/squashfs-root /opt/freecad && \
    rm -f /tmp/FreeCAD.AppImage
# Lien ciblé sur le seul binaire utile plutôt que d'ajouter tout /opt/freecad/usr/bin
# au PATH : ce dossier contient aussi ses propres `python`/`pip` (Python 3.11 embarqué,
# sans Django ni cadquery) qui shadowerait silencieusement le python système 3.12 du
# reste du backend si le dossier entier passait devant lui dans le PATH — reproduit
# et corrigé au Lot 5.0 (ModuleNotFoundError sur cadquery, `python` résolvait vers
# l'interpréteur embarqué de FreeCAD).
RUN ln -s /opt/freecad/usr/bin/freecadcmd /usr/local/bin/freecadcmd
ENV QT_QPA_PLATFORM=offscreen

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --break-system-packages -r requirements.txt
COPY . .
EXPOSE 8000
# gunicorn et non runserver (serveur de développement). Réglages et raisons :
# gunicorn.conf.py.
# `enregistrer_ia` envoie lab-ai.json à oauth-hub (contrats modal-ia I1.4, atelier-3d-modal I4) ;
# il ne fait jamais échouer le démarrage ; un échec de migrate, si (gunicorn ne démarre pas).
# Le worker Celery a sa propre commande (docker-compose.yml) : il n'enregistre rien.
CMD ["sh", "-c", "python manage.py migrate --no-input && { python manage.py enregistrer_ia || true; } && exec gunicorn -c gunicorn.conf.py config.wsgi:application"]
