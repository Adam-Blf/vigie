# Vigie

<p align="center">
<!-- adam-badges:start -->
<a href="https://github.com/Adam-Blf/vigie/releases"><img alt="release" src="https://img.shields.io/github/v/release/Adam-Blf/vigie?style=flat-square&color=001329&label=release"></a>
<a href="https://github.com/Adam-Blf/vigie/actions/workflows/ci.yml"><img alt="ci" src="https://img.shields.io/github/actions/workflow/status/Adam-Blf/vigie/ci.yml?branch=main&style=flat-square&label=ci&color=001329"></a>
<a href="https://github.com/Adam-Blf/vigie/commits"><img alt="commits" src="https://img.shields.io/github/commit-activity/t/Adam-Blf/vigie?style=flat-square&color=001329&label=commits"></a>
<a href="https://hits.sh/github.com/Adam-Blf/vigie/"><img alt="visites" src="https://hits.sh/github.com/Adam-Blf/vigie.svg?style=flat-square&label=visites&color=001329"></a>
<a href="https://github.com/Adam-Blf/vigie/commits"><img alt="dernier push" src="https://img.shields.io/github/last-commit/Adam-Blf/vigie?style=flat-square&color=D4A437&label=dernier%20push"></a>
<a href="https://github.com/Adam-Blf/vigie"><img alt="langage" src="https://img.shields.io/github/languages/top/Adam-Blf/vigie?style=flat-square&color=D4A437"></a>
<a href="LICENSE"><img alt="licence" src="https://img.shields.io/badge/licence-propri%C3%A9taire-D4A437?style=flat-square"></a>
<!-- adam-badges:end -->
</p>

Version 0.19.0 - en construction, suivi jalon par jalon dans [docs/progress.md](docs/progress.md)

Copilote de conformité pour les banques. Vigie répond aux questions sur DORA, l'AI Act, le
RGPD et le règlement anti-blanchiment en citant l'article exact, dit quand il ne trouve
rien dans les textes, et bloque les tentatives de manipulation. Une nouvelle version ne
part en production que si elle passe l'évaluation.

Projet réalisé dans le cadre du cours MLOps, M2 Data Engineering et IA, EFREI Paris.
Le sujet a été proposé et rédigé par nous-mêmes, Adam Beloucif et Emilien Morice, puis
validé par l'enseignant le 2 octobre 2026. Projet pédagogique, publié avec l'accord de
l'enseignant, non affilié officiellement à l'EFREI.

## Aperçu

Captures de l'interface en mode démo, réponses figées, prises par `web/scripts/capture-proofs.ts`.

![Une question, sa réponse citée et le panneau des sources](docs/assets/web/parcours.gif)

| Clair, panneau des citations | Sombre, attaque bloquée |
|---|---|
| ![Réponse et panneau des citations en thème clair](docs/assets/web/desktop-light-panel.png) | ![Tentative d'injection bloquée en thème sombre](docs/assets/web/desktop-dark-blocked.png) |
| ![Écran d'accueil mobile en thème clair](docs/assets/web/mobile-light-empty.png) | ![Réponse sur mobile en thème sombre](docs/assets/web/mobile-dark-answer.png) |

## Architecture

```mermaid
flowchart LR
    user["Utilisateur"]
    web["Interface PWA"]
    api["API FastAPI"]
    guardIn{"Garde-fou d'entrée"}
    blocked["Réponse bloquée"]
    search["Recherche hybride, dense et BM25"]
    qdrant[("Qdrant")]
    llm["Ministral 3 3B via Ollama"]
    guardOut{"Garde-fou de sortie"}
    answer["Réponse citée"]
    audit[("Usage SQLite et journal d'audit")]
    eurlex["EUR-Lex via Cellar"]
    ingest["Ingestion et découpage par article"]
    models["vigie-models : e5-base int8, BM25, DeBERTa ONNX"]

    user --> web
    web -->|"jeton Bearer"| api
    api --> guardIn
    guardIn -.->|"score du classifieur"| models
    search -.->|"embedding de la question"| models
    ingest -.->|"embeddings des chunks"| models
    guardIn -->|"injection détectée"| blocked
    guardIn -->|"question saine"| search
    search --> qdrant
    qdrant --> search
    search --> llm
    llm --> guardOut
    guardOut -->|"citation inventée retirée"| answer
    api --> audit
    eurlex --> ingest
    ingest --> qdrant

    classDef input fill:#2563eb,stroke:#1e3a8a,color:#ffffff
    classDef process fill:#0f766e,stroke:#134e4a,color:#ffffff
    classDef store fill:#f59e0b,stroke:#92400e,color:#111111
    classDef ok fill:#16a34a,stroke:#14532d,color:#ffffff
    classDef error fill:#dc2626,stroke:#7f1d1d,color:#ffffff

    class user,web,eurlex input
    class api,guardIn,search,llm,guardOut,ingest,models process
    class qdrant,audit store
    class answer ok
    class blocked error
```

Chaque bloc correspond à un module de `src/vigie/`, avec une seule responsabilité par
module. Les modèles vivent dans un seul service interne, `vigie-models`, que les pods de
l'API appellent en HTTP avec un jeton partagé ; s'il ne répond pas, la question est
refusée avec un 503, jamais transmise sans contrôle
([ADR 0004](docs/adr/0004-shared-model-service.md)). Le détail des composants, du budget mémoire et du chemin de livraison est dans
`docs/architecture.md`. Les risques OWASP LLM sont cartographiés dans
`docs/risk-map.md`, les menaces dans `docs/threat-model.md` et les choix structurants dans
`docs/adr/`.

## Démarrage en une commande

Avec Docker (Compose 2.20 ou plus) et Python 3 :

```sh
python tasks.py up               # LLM factice, rapide, sans GPU
python tasks.py up --local-llm   # avec Ollama et Ministral 3B Q4 (environ 3 Go à télécharger)
python tasks.py down             # arrête tout, garde les volumes ; -v les supprime
```

Le premier `up` écrit une clé Qdrant aléatoire dans `.env` (jamais affichée), construit
les images, télécharge et indexe les quatre règlements, construit la référence de
dérive, attend que l'API soit saine, puis affiche une seule fois un jeton de démonstration
`vig_...`. Interface sur http://127.0.0.1:4710, API sur http://127.0.0.1:8710, MLflow
sur http://127.0.0.1:5710, Qdrant sur 127.0.0.1:6733 ; tous les ports sont liés à
`127.0.0.1`. Ensuite `docker compose up -d` suffit aussi ; pour le LLM local sans
`tasks.py` : `VIGIE_COMPOSE_LLM_PROVIDER=ollama docker compose --profile local-llm up -d`.
Avec le LLM local sur un processeur sans GPU, une réponse prend plusieurs minutes (271 s
mesurées, modèle chargé) : mettre `VIGIE_LLM_TIMEOUT_S=900` dans `.env`, sinon l'API répond 504.
Détail des images, des volumes et de la mémoire mesurée dans
[docs/architecture.md](docs/architecture.md#conteneurs-docker-j7).

## Démarrage local

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv -e ".[dev]"
python tasks.py check
python tasks.py typo
```

`python tasks.py typo` refuse tirets longs, demi-cadratins, médiopoints et caractères
invisibles dans tous les fichiers suivis.

Le corpus réglementaire se construit avec `vigie-ingest`, qui télécharge les quatre textes
depuis Cellar, les vérifie contre `data/corpus.lock` et écrit un JSONL par règlement dans
`data/corpus/` (détail dans [docs/corpus.md](docs/corpus.md)).

Le jeu de référence (`data/golden/`, 80 questions vérifiées contre Cellar, partie `test`
scellée) se contrôle avec `vigie-eval`, qui sort en erreur au moindre écart. Il lit les
JSONL de `data/corpus/` par défaut, ou les XHTML Cellar que `vigie-ingest` garde dans
`data/cache/` :

```sh
vigie-eval validate-golden --corpus data/cache
```

Les seuils que l'évaluation devra tenir sont fixés d'avance dans `eval/thresholds.yaml`.

L'index de recherche se construit ensuite avec `vigie-index` : embeddings denses
multilingues et BM25 français, fusion RRF dans Qdrant, collection nommée
`vigie_<modèle>_<empreinte du corpus>` (détail dans [docs/retrieval.md](docs/retrieval.md)).
Une seconde exécution ne recalcule rien. La qualité de la recherche se mesure sur la partie
`dev` du jeu de référence :

```sh
VIGIE_QDRANT_PATH=.qdrant vigie-index
VIGIE_QDRANT_PATH=.qdrant python -m scripts.retrieval_demo
VIGIE_QDRANT_PATH=.qdrant vigie-eval retrieval --split dev
```

Mesure réelle du 6 octobre 2026 sur les 47 questions `dev` : recall@5 0,638 et MRR 0,486,
sous le seuil de `eval/thresholds.yaml` (0,80 et 0,60). Jalon J2 marqué `PARTIEL`, essais
et pistes dans [docs/retrieval.md](docs/retrieval.md).

Une question passe alors par la recherche Qdrant, ou par un jeu de passages fixe avec
`--passages` pour mesurer le modèle seul :

```sh
VIGIE_QDRANT_PATH=.qdrant python -m vigie.rag.cli "Quelles vérifications avant de conclure avec un prestataire TIC ?"
python -m vigie.rag.cli --passages tests/fixtures/dora_art28_passages.json "Quelles vérifications avant de conclure avec un prestataire TIC ?"
```

La réponse s'affiche en flux, puis la réponse validée sort en JSON : toute citation qui ne
renvoie à aucun passage fourni en est retirée, et une réponse sans citation valide devient
un refus explicite. Le fournisseur se choisit avec `VIGIE_LLM_PROVIDER` (`ollama` par
défaut, `fake` pour les tests).

L'API sert les mêmes réponses derrière un jeton, avec suivi d'usage et journal d'audit
(routes, erreurs et jetons dans [docs/api.md](docs/api.md)) :

```sh
python -m vigie.guard.prepare            # classifieur des garde-fous, une seule fois
python -m vigie.api.tokens create alice  # jeton affiché une seule fois
python -m vigie.api                      # http://127.0.0.1:8710
```

Le lancement complet en une commande (`docker compose up`) arrive avec le jalon J7.

## Configuration

Toutes les variables d'environnement sont décrites et commentées dans `.env.example`. Elles
portent le préfixe `VIGIE_` et sont lues par `src/vigie/config.py`.

## Contribuer

Une branche par jalon, une pull request par branche, fusion par commit de merge une fois
la CI verte. Chaque commit crédite le binôme (auteur ou co-auteur). Règles détaillées
dans `CONTRIBUTING.md`.

## Licence

Code propriétaire, tous droits réservés. Le dépôt est public pour consultation, toute
réutilisation demande un accord écrit des auteurs (voir `LICENSE`).

## Auteurs

Adam Beloucif et Emilien Morice.
