# ADR 0004. Service de modèles partagé `vigie-models`

- **Statut** : accepté
- **Date** : 2026-10-08
- **Décision** : Adam Beloucif, le 8 octobre 2026, après lecture de
  [memory-options.md](../memory-options.md) (PR #33)
- **Auteurs** : Adam Beloucif, Emilien Morice

## Contexte

Le brief (section 11.7) plafonne la somme des `requests` du nœud unique à 8,5 Go et compte
3 pods d'API au plus (HPA 2 plus 1 canary). Chaque pod de l'API chargeait jusqu'ici ses
propres modèles : l'embedding dense et le classifieur DeBERTa du garde-fou d'entrée, deux
sessions ONNX Runtime qui font 83 à 86 % de la mémoire du pod.

Côté qualité, une seule configuration mesurée franchit les planchers de recherche de
`eval/thresholds.yaml` (recall@5 au moins 0,80, MRR au moins 0,60) sur la partie `dev` :
**e5-base int8 par canal**, chunks de 350 mots, garde anglais, poids dense 3 (run o de
[evaluation.md](../evaluation.md), la configuration l passée en int8 par canal), avec
0,809 et 0,655. Elle avait été refusée le 7 octobre sur la seule mémoire du pod.

Mesures du 7 octobre 2026 en conteneurs Linux, 20 questions par `POST /v1/ask` avec le LLM
factice, `docker stats` au repos et pic cgroup entre parenthèses
([memory-options.md](../memory-options.md), sorties dans
[proofs/J8/memory-options/raw/](../proofs/J8/memory-options/raw/)). La pile compte les
autres composants pour 5,78 Go (k3s, Ollama, Qdrant, MLflow, Prometheus, Argo et Flux, web).

| Option | Pod de l'API | Pile au pic, 3 pods d'API | recall@5 / MRR `dev` | Latence ajoutée |
|---|---|---|---|---|
| A. Statu quo J7, MiniLM fastembed | 978 Mio (1 130) | 8,71 Go, au-dessus du plafond | 0,638 / 0,486 | aucune |
| A2. MiniLM int8 du J12 | 832 Mio (969) | 8,28 Go | 0,638 / 0,509 | aucune |
| B. e5-base int8 par canal dans chaque pod | 992 Mio (1 128) | 8,76 Go, au-dessus du plafond | **0,809 / 0,655** | aucune |
| C. Réglages ONNX Runtime et allocateur | aucun gain au-delà de 10 Mio | inchangée | inchangés | aucune |
| D. Service partagé, e5-base int8 | 113 Mio (177), plus `vigie-models` 951 Mio (1 085) | 7,07 Go ; 8,02 Go avec 2 répliques de `vigie-models` | **0,809 / 0,655** | 5 à 10 ms par question |

## Options

- **A, statu quo avec limites relevées** : tient 8,5 Go à 2 pods d'API seulement, et le
  rappel reste sous les planchers.
- **A2, MiniLM int8** : le plus petit pas pour rentrer dans le budget, mais le rappel reste
  sous les planchers.
- **B, e5-base int8 dans chaque pod** : passe les planchers, dépasse 8,5 Go à 3 pods, tient
  à 2 pods en retirant soit la montée en charge, soit le pod du canary.
- **C, réglages** : mesurés sans effet, ils ne changent le verdict d'aucune option.
- **D, service partagé** : la mémoire des modèles ne croît plus avec le nombre de pods de
  l'API, ce qui garde e5-base, 3 pods d'API et 2 répliques de `vigie-models` sous 8,5 Go.

## Décision

Adam retient l'**option D** le 8 octobre 2026.

- Un service dédié, `vigie-models` (`src/vigie/models_service/`), charge une fois
  l'embedding dense **e5-base int8 par canal** (fenêtre de 512 jetons, export de
  `feat/evaluation`), le BM25 qui l'accompagne (1 Mio) et le classifieur DeBERTa ONNX du
  garde-fou, sans torch à l'exécution. Il expose l'embedding et le score du garde-fou en
  HTTP, interne au cluster seulement.
- Les pods de l'API ne chargent plus aucun modèle (113 Mio mesurés) et appellent
  `vigie-models` avec un délai court, une seule nouvelle tentative et un jeton partagé
  entre services, lu dans l'environnement et jamais versionné.
- **Le garde-fou échoue fermé** : si le score du garde-fou ne peut pas être obtenu, la
  question est refusée avec un 503 et `Retry-After`, jamais transmise sans contrôle. Une
  question sans embedding ne peut pas non plus être cherchée, elle reçoit le même 503.
- La configuration déployée devient celle du run o : `intfloat/multilingual-e5-base` int8,
  chunks de 350 mots, garde anglais, poids dense 3. Les planchers de qualité de
  `eval/thresholds.yaml` restent inchangés.
- La règle mémoire `dense_embedding` de `eval/thresholds.yaml` est réécrite pour cette
  architecture **avant** la mesure finale de la pile (commit séparé) : un pod de l'API et un
  pod de `vigie-models` sous des `limits` explicites, fixées à partir des mesures avec une
  marge, et la pile au pic sous 8,5 Go.

## Conséquences

- **Un saut réseau de plus** : 2,5 à 3,2 ms en médiane par appel, deux appels par question
  (garde-fou, embedding), soit 5 à 10 ms. Négligeable devant la génération, mais compté
  dans le budget de 500 ms au p95 du test de charge.
- **Un nouveau point de panne.** Sans `vigie-models`, aucune question n'aboutit : l'API
  répond 503 et sa sonde `/readyz` passe à faux, ce qui la retire du trafic. Deux
  répliques et un `PodDisruptionBudget` (`minAvailable: 1`) évitent qu'un redémarrage ou
  un drainage du nœud coupe le service.
- **Deux répliques** de `vigie-models` coûtent environ 0,95 Go de plus que le service seul :
  la pile mesurée reste sous 8,5 Go avec 3 pods d'API.
- **NetworkPolicy** : seuls les pods de l'API et le Job d'ingestion joignent le port de
  `vigie-models`, et Prometheus seulement son port de métriques. Le jeton entre services reste nécessaire,
  la NetworkPolicy ne protège pas d'un pod de l'API compromis qui appellerait autre chose.
- **Un CPU d'inférence partagé** que l'HPA de l'API ne fait pas grandir : sous forte
  charge, la file d'attente se forme dans `vigie-models`, d'où le délai court côté client.
- **Changer de modèle dense** devient un déploiement de `vigie-models` et une
  réindexation, plus un canary de l'API. Le brief (11.8) ne fait porter le canary que sur
  le prompt ou `top_k`, ce qui reste compatible. L'API refuse de démarrer si
  l'identifiant d'embedding annoncé par `vigie-models` diffère de celui que ses réglages
  attendent, pour ne jamais interroger une collection avec des vecteurs d'un autre modèle.
- **Le Job d'ingestion** encodait tout le corpus avec e5-base dans son propre processus et a
  atteint 4,3 Gio pendant l'indexation, en lots de 32 textes. La taille de lot de
  l'encodeur passe d'abord à 4 (`VIGIE_DENSE_BATCH_SIZE`). Puis, constat fait en écrivant
  les manifestes le 8 octobre : même réduit, un second e5-base dans le Job ne tient pas la
  somme des `limits` du nœud (10,5 Go), qui compte le Job avec le reste. Le Job tourne donc
  sur l'image de l'API, sans modèle, et fait encoder les chunks par `vigie-models`, 16 par
  appel. Sa `limit` et le pic de `vigie-models` pendant l'indexation sont fixés à partir de
  la mesure. La NetworkPolicy de `vigie-models` admet donc aussi le Job d'ingestion.
- **La référence de dérive** se construit désormais avec le même embedder que la
  recherche, préfixes e5 compris : fastembed ne connaît pas `multilingual-e5-base`.
