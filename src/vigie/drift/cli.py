"""``vigie-drift build-reference``: write the two ``.npy`` files the monitor loads.

The questions come from ``data/golden/questions.jsonl`` and the anchors from the corpus
chunks in ``data/corpus/``. Either one falls back to the drift test fixture while the
real files are missing, and the summary says which source was used.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from vigie.config import Settings
from vigie.drift.embedder import Embedder, FastEmbedEmbedder, SearchDense
from vigie.drift.reference import ReferenceSet
from vigie.drift.sources import load_passages, load_questions
from vigie.models_service.client import expected_embedding_id, search_embedder


def _parser(settings: Settings) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vigie-drift")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build-reference", help="embed golden questions and corpus")
    build.add_argument("--questions", type=Path, help="golden JSONL or drift fixture JSON")
    build.add_argument(
        "--corpus", type=Path, action="append", default=[], help="chunk JSONL file or directory"
    )
    build.add_argument("--reference-out", type=Path, default=settings.drift_reference_path)
    build.add_argument("--anchors-out", type=Path, default=settings.drift_anchors_path)
    build.add_argument(
        "--skip-if-current",
        action="store_true",
        help="do nothing when the reference was built with the same embedding",
    )
    build.add_argument(
        "--model", default=None, help="a fastembed model; by default the search embedder itself"
    )
    return parser


def _shown(path: Path, root: Path) -> str:
    """Path relative to the working directory when possible, so logs stay portable."""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def main(
    argv: Sequence[str] | None = None,
    embedder: Embedder | None = None,
    root: Path | None = None,
) -> int:
    settings = Settings()
    args = _parser(settings).parse_args(argv)
    base = root if root is not None else Path.cwd()

    reference_out = base / args.reference_out
    anchors_out = base / args.anchors_out
    # EN: the stamp names the embedding of the reference; a new model rebuilds it.
    # FR : le tampon nomme l'embedding de la référence ; un nouveau modèle la reconstruit.
    stamp = reference_out.with_suffix(".embedding")
    built_with = f"fastembed:{args.model}" if args.model else expected_embedding_id(settings)
    current = stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == built_with
    if args.skip_if_current and embedder is None and current and anchors_out.is_file():
        print(f"drift reference already built with {built_with}")
        return 0

    questions, question_source = load_questions(args.questions, base)
    passages, passage_sources = load_passages(args.corpus, base)
    anchors: Embedder | None = None
    if embedder is not None:
        model = embedder
    elif args.model:
        model = FastEmbedEmbedder(args.model)
    else:
        # EN: the embedder of the search, e5 prefixes and int8 export included (ADR 0004).
        # FR : l'embedder de la recherche, préfixes e5 et export int8 compris (ADR 0004).
        search = search_embedder(settings)
        model = SearchDense(search, as_queries=True)
        anchors = SearchDense(search, as_queries=False)
    reference = ReferenceSet.from_texts(
        model,
        questions=questions,
        anchor_texts=[passage.text for passage in passages],
        anchor_groups=[passage.regulation for passage in passages],
        anchor_embedder=anchors,
    )
    reference.save(reference_out, anchors_out)
    if embedder is None:
        stamp.write_text(f"{built_with}\n", encoding="utf-8")

    print(f"questions: {len(questions)} from {_shown(question_source, base)}")
    sources = ", ".join(_shown(path, base) for path in passage_sources)
    print(f"anchors: {reference.anchors.shape[0]} from {len(passages)} passages in {sources}")
    print(f"wrote {_shown(reference_out, base)} and {_shown(anchors_out, base)}")
    return 0


if __name__ == "__main__":  # pragma: no cover - thin entry point
    raise SystemExit(main())
